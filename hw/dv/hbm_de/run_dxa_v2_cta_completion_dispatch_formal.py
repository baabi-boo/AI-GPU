#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded leaf-only DXA CTA dispatch proof and reachability gate.

Uses incremental Bitwuzla BMC for the sealed baseline and separate Yosys
SAT jobs for covers and causal counterexamples. The harness uses 1 and 3 CTAs,
2-bit tags and 2-bit LMEM addresses. No liveness, full-width, or device claim.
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
LEAF = Path("hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv")
TOP = "formal_dxa_v2_cta_completion_dispatch"
HARNESS = DV / f"{TOP}.sv"
SOURCES = (LEAF, HARNESS, DV / Path(__file__).name, DV / "run_dxa_v2_completion_receiver.py")
DEPTH, BASE_ASSERTIONS = 32, 32
MAX_SECONDS, ELAB_SECONDS, COVER_SECONDS, VERSION_SECONDS = 180, 60, 30, 10
COVERS = (
    "cover_sparse_out_of_order", "cover_held_success", "cover_held_error", "cover_preflight",
    "cover_partial_transfer", "cover_full_transfer", "cover_zero_transfer", "cover_poison_armed",
    "cover_poison_unarmed", "cover_foreign_success", "cover_reuse", "cover_single_cta",
)
MUTANTS = {
    "early_aggregate": (
        "    assign agg_valid = !reset && state_r == AGGREGATE;",
        "    assign agg_valid = !reset && (state_r == AGGREGATE || state_r == DELIVER_CTA);",
    ),
    "discard_stalled_peer": (
        "    wire [NUM_CTA-1:0] after_cta = pending_r & ~cta_ready;",
        "    wire [NUM_CTA-1:0] after_cta = (|(pending_r & cta_ready)) ? '0 : pending_r;",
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
SMT2_ASSERTION = re.compile(r"^; yosys-smt2-assert ([0-9]+)(?:[ \t]|$)", re.MULTILINE)
SMTBMC_PREFIX = re.compile(r"^##[ \t]+[0-9]+:[0-9]{2}:[0-9]{2}[ \t]+")
SMTBMC_STEP = re.compile(r"Checking (assumptions|assertions) in step ([0-9]+)\.\.")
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


def smtbmc_verdict(transcript):
    messages = [SMTBMC_PREFIX.sub("", line.strip()) for line in transcript.splitlines()]
    solvers = [line for line in messages if "Solver:" in line]
    statuses = [line for line in messages if "Status:" in line]
    steps = [SMTBMC_STEP.fullmatch(line) for line in messages
             if "Checking assumptions in step" in line or "Checking assertions in step" in line]
    if solvers != ["Solver: bitwuzla"] or statuses != ["Status: PASSED"]:
        raise GateError("invalid_smtbmc_status", "expected one Bitwuzla solver record and one PASSED result")
    expected = [(kind, str(step)) for step in range(DEPTH + 1) for kind in ("assumptions", "assertions")]
    if any(match is None for match in steps) or [match.groups() for match in steps] != expected:
        raise GateError("incomplete_bmc_steps", "presat and assertion checks must cover each ordered step from 0 to 32")
    if messages.index("Status: PASSED") < max(i for i, line in enumerate(messages) if SMTBMC_STEP.fullmatch(line)):
        raise GateError("early_smtbmc_status", "PASSED did not follow the last assertion check")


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
    prefix = "##   0:00:00  "
    bmc_steps = [f"Checking {kind} in step {step}.." for step in range(DEPTH + 1)
                 for kind in ("assumptions", "assertions")]
    positive = "".join(prefix + line + "\n" for line in ("Solver: bitwuzla", *bmc_steps, "Status: PASSED"))
    smtbmc_verdict(positive)
    bad_bmc = (
        positive.replace("Solver: bitwuzla", "Solver: z3"),
        positive.replace("Status: PASSED", "Status: UNKNOWN"),
        positive + prefix + "Status: FAILED\n",
        positive.replace(prefix + "Checking assertions in step 32..\n", ""),
        positive.replace(prefix + "Checking assumptions in step 17..\n", ""),
        positive.replace("Checking assertions in step 32..", "Checking assertions in step 31.."),
        prefix + "Status: PASSED\n" + positive.replace(prefix + "Status: PASSED\n", ""),
    )
    for transcript in bad_bmc:
        try:
            smtbmc_verdict(transcript)
        except GateError:
            continue
        raise GateError("parser_control_failed", "incremental proof parser accepted a negative control")
    return len(cases) + len(bad_bmc)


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

    @staticmethod
    def suite_tool(suite, requested, filename, label, tools):
        launcher = executable(requested)
        standard_path = suite / "bin" / filename
        canonical = standard_path.resolve(strict=True)
        if launcher.resolve(strict=True) != canonical or not canonical.is_relative_to(suite):
            raise GateError("unpinned_tool_bundle", f"{label} must be selected from the same OSS CAD suite")
        if filename == "bitwuzla":
            with standard_path.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    raise GateError("unpinned_solver", "Bitwuzla must be the suite's native ELF solver")
            tools["bitwuzla_solver"] = standard_path
        else:
            backend = suite / "libexec" / filename
            if not backend.resolve(strict=True).is_relative_to(suite):
                raise GateError("unpinned_tool_bundle", "SMTBMC backend must belong to the same suite")
            tools[f"{label}_launcher"] = standard_path
            tools[f"{label}_backend"] = backend
        return standard_path

    def verify(self):
        self.sample(START)
        temp = self.out / "tmp"
        temp.mkdir()
        self.env = dict(os.environ, LC_ALL="C", TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE="1")
        for key in ("YOSYS_DATDIR", "YOSYS_PLUGIN_DIR", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME"):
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
        self.smtbmc = self.suite_tool(suite, self.args.smtbmc, "yosys-smtbmc", "smtbmc", tool_paths)
        self.suite_tool(suite, self.args.bitwuzla, "bitwuzla", "bitwuzla", tool_paths)
        self.env["PATH"] = os.pathsep.join((str(suite / "bin"), os.defpath, self.env.get("PATH", "")))
        for name in ("smtio", "ywio"):
            helper = suite / "share/yosys/python3" / f"{name}.py"
            if not helper.resolve(strict=True).is_relative_to(suite):
                raise GateError("unpinned_tool_bundle", "SMTBMC Python helper must belong to the same suite")
            tool_paths[f"smtbmc_{name}"] = helper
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

        self.y("baseline.smt2", f"read_rtlil design.il; hierarchy -check -top {TOP}; dffunmap; "
               f"select -assert-count {n} t:$assert; write_smt2 -wires dispatcher.smt2", case)
        smt2 = case / "dispatcher.smt2"
        assertion_ids = [int(number) for number in SMT2_ASSERTION.findall(smt2.read_text(encoding="utf-8"))]
        if len(assertion_ids) != n or len(set(assertion_ids)) != n:
            raise GateError("wrong_smt2_assertions", "SMT2 export did not carry exactly the lowered assertion set")
        smt2_seal = digest(smt2)
        bmc = self.invoke("baseline.bmc",
                          [self.smtbmc, "-s", "bitwuzla", "--presat", "-m", TOP, "-t", DEPTH + 1, smt2.name], case)
        smtbmc_verdict(bmc)
        self.receipt["proof"] = {
            "engine": "yosys-smtbmc", "solver": "bitwuzla", "presat": True,
            "assertion_cells": n, "smt2_assertions": len(assertion_ids), "checked_step_range": [0, DEPTH],
            "checked_step_count": DEPTH + 1, "rtlil_sha256": netlist_seal, "smt2_sha256": smt2_seal,
        }
        covers = self.receipt["covers"]
        for goal in COVERS:
            self.y(goal, read_design(n) + f"sat -seq {DEPTH} -set-assumes "
                   f"-set-at {DEPTH} {goal} 1 -show {goal}", case, marker=MODEL, cover=goal, limit=COVER_SECONDS)
            covers[goal] = {"step": DEPTH, "observed_bit": 1}
        if digest(netlist) != netlist_seal:
            raise GateError("changed_rtlil", "baseline netlist changed between proof and covers")

        proof = f"sat -seq {DEPTH} -set-assumes -prove-asserts -verify -show-ports"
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
                or digest(netlist) != netlist_seal or digest(smt2) != smt2_seal):
            raise GateError("changed_sealed_inputs", "source, tool or baseline artifact changed during the gate")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
    parser.add_argument("--yosys", required=True, help="Pinned OSS CAD suite bin/yosys launcher")
    parser.add_argument("--slang-plugin", required=True, type=Path, help="Slang plugin in that same suite")
    parser.add_argument("--smtbmc", required=True, help="Same-suite bin/yosys-smtbmc launcher")
    parser.add_argument("--bitwuzla", required=True, help="Same-suite bin/bitwuzla solver")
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
        "scope": "bounded DXA CTA dispatch leaf; symbolic independent CTA/aggregate ready, startup reset, no stock/device path",
        "geometry": {"cta_counts": [1, 3], "tag_bits": 2, "lmem_address_bits": 2, "count_bits": 3},
        "depth": DEPTH,
        "basis": "incremental BMC of all lowered harness assertions; SAT covers and causal negative controls; "
                 "no liveness, full-width equivalence or generic synthesis claim",
        "steps": {}, "covers": {}, "negative_controls": {},
        "coverage_notes": {
            "cover_sparse_out_of_order": "in mask 0b101, CTA2 accepts while CTA0 is not ready; both settle before success",
            "held": "aggregate waits at least two cycles before acceptance",
            "poison": "earlier malformed arm or same-edge owner arm can poison",
            "cover_foreign_success": "foreign traffic may coincide with the owned terminal",
            "cover_full_transfer": "full counts and nonzero codec diagnostic remain a transfer failure",
            "cover_reuse": "same-tag reuse after retirement; no epoch or stale same-tag detection claim",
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
    print(f"DXA CTA completion dispatch bounded formal {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
